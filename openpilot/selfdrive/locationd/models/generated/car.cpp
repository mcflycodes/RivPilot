#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_7549413478229087964) {
   out_7549413478229087964[0] = delta_x[0] + nom_x[0];
   out_7549413478229087964[1] = delta_x[1] + nom_x[1];
   out_7549413478229087964[2] = delta_x[2] + nom_x[2];
   out_7549413478229087964[3] = delta_x[3] + nom_x[3];
   out_7549413478229087964[4] = delta_x[4] + nom_x[4];
   out_7549413478229087964[5] = delta_x[5] + nom_x[5];
   out_7549413478229087964[6] = delta_x[6] + nom_x[6];
   out_7549413478229087964[7] = delta_x[7] + nom_x[7];
   out_7549413478229087964[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_6414467327120258748) {
   out_6414467327120258748[0] = -nom_x[0] + true_x[0];
   out_6414467327120258748[1] = -nom_x[1] + true_x[1];
   out_6414467327120258748[2] = -nom_x[2] + true_x[2];
   out_6414467327120258748[3] = -nom_x[3] + true_x[3];
   out_6414467327120258748[4] = -nom_x[4] + true_x[4];
   out_6414467327120258748[5] = -nom_x[5] + true_x[5];
   out_6414467327120258748[6] = -nom_x[6] + true_x[6];
   out_6414467327120258748[7] = -nom_x[7] + true_x[7];
   out_6414467327120258748[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_8325074459795025472) {
   out_8325074459795025472[0] = 1.0;
   out_8325074459795025472[1] = 0.0;
   out_8325074459795025472[2] = 0.0;
   out_8325074459795025472[3] = 0.0;
   out_8325074459795025472[4] = 0.0;
   out_8325074459795025472[5] = 0.0;
   out_8325074459795025472[6] = 0.0;
   out_8325074459795025472[7] = 0.0;
   out_8325074459795025472[8] = 0.0;
   out_8325074459795025472[9] = 0.0;
   out_8325074459795025472[10] = 1.0;
   out_8325074459795025472[11] = 0.0;
   out_8325074459795025472[12] = 0.0;
   out_8325074459795025472[13] = 0.0;
   out_8325074459795025472[14] = 0.0;
   out_8325074459795025472[15] = 0.0;
   out_8325074459795025472[16] = 0.0;
   out_8325074459795025472[17] = 0.0;
   out_8325074459795025472[18] = 0.0;
   out_8325074459795025472[19] = 0.0;
   out_8325074459795025472[20] = 1.0;
   out_8325074459795025472[21] = 0.0;
   out_8325074459795025472[22] = 0.0;
   out_8325074459795025472[23] = 0.0;
   out_8325074459795025472[24] = 0.0;
   out_8325074459795025472[25] = 0.0;
   out_8325074459795025472[26] = 0.0;
   out_8325074459795025472[27] = 0.0;
   out_8325074459795025472[28] = 0.0;
   out_8325074459795025472[29] = 0.0;
   out_8325074459795025472[30] = 1.0;
   out_8325074459795025472[31] = 0.0;
   out_8325074459795025472[32] = 0.0;
   out_8325074459795025472[33] = 0.0;
   out_8325074459795025472[34] = 0.0;
   out_8325074459795025472[35] = 0.0;
   out_8325074459795025472[36] = 0.0;
   out_8325074459795025472[37] = 0.0;
   out_8325074459795025472[38] = 0.0;
   out_8325074459795025472[39] = 0.0;
   out_8325074459795025472[40] = 1.0;
   out_8325074459795025472[41] = 0.0;
   out_8325074459795025472[42] = 0.0;
   out_8325074459795025472[43] = 0.0;
   out_8325074459795025472[44] = 0.0;
   out_8325074459795025472[45] = 0.0;
   out_8325074459795025472[46] = 0.0;
   out_8325074459795025472[47] = 0.0;
   out_8325074459795025472[48] = 0.0;
   out_8325074459795025472[49] = 0.0;
   out_8325074459795025472[50] = 1.0;
   out_8325074459795025472[51] = 0.0;
   out_8325074459795025472[52] = 0.0;
   out_8325074459795025472[53] = 0.0;
   out_8325074459795025472[54] = 0.0;
   out_8325074459795025472[55] = 0.0;
   out_8325074459795025472[56] = 0.0;
   out_8325074459795025472[57] = 0.0;
   out_8325074459795025472[58] = 0.0;
   out_8325074459795025472[59] = 0.0;
   out_8325074459795025472[60] = 1.0;
   out_8325074459795025472[61] = 0.0;
   out_8325074459795025472[62] = 0.0;
   out_8325074459795025472[63] = 0.0;
   out_8325074459795025472[64] = 0.0;
   out_8325074459795025472[65] = 0.0;
   out_8325074459795025472[66] = 0.0;
   out_8325074459795025472[67] = 0.0;
   out_8325074459795025472[68] = 0.0;
   out_8325074459795025472[69] = 0.0;
   out_8325074459795025472[70] = 1.0;
   out_8325074459795025472[71] = 0.0;
   out_8325074459795025472[72] = 0.0;
   out_8325074459795025472[73] = 0.0;
   out_8325074459795025472[74] = 0.0;
   out_8325074459795025472[75] = 0.0;
   out_8325074459795025472[76] = 0.0;
   out_8325074459795025472[77] = 0.0;
   out_8325074459795025472[78] = 0.0;
   out_8325074459795025472[79] = 0.0;
   out_8325074459795025472[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_7025064177771911075) {
   out_7025064177771911075[0] = state[0];
   out_7025064177771911075[1] = state[1];
   out_7025064177771911075[2] = state[2];
   out_7025064177771911075[3] = state[3];
   out_7025064177771911075[4] = state[4];
   out_7025064177771911075[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_7025064177771911075[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_7025064177771911075[7] = state[7];
   out_7025064177771911075[8] = state[8];
}
void F_fun(double *state, double dt, double *out_6019106352964118434) {
   out_6019106352964118434[0] = 1;
   out_6019106352964118434[1] = 0;
   out_6019106352964118434[2] = 0;
   out_6019106352964118434[3] = 0;
   out_6019106352964118434[4] = 0;
   out_6019106352964118434[5] = 0;
   out_6019106352964118434[6] = 0;
   out_6019106352964118434[7] = 0;
   out_6019106352964118434[8] = 0;
   out_6019106352964118434[9] = 0;
   out_6019106352964118434[10] = 1;
   out_6019106352964118434[11] = 0;
   out_6019106352964118434[12] = 0;
   out_6019106352964118434[13] = 0;
   out_6019106352964118434[14] = 0;
   out_6019106352964118434[15] = 0;
   out_6019106352964118434[16] = 0;
   out_6019106352964118434[17] = 0;
   out_6019106352964118434[18] = 0;
   out_6019106352964118434[19] = 0;
   out_6019106352964118434[20] = 1;
   out_6019106352964118434[21] = 0;
   out_6019106352964118434[22] = 0;
   out_6019106352964118434[23] = 0;
   out_6019106352964118434[24] = 0;
   out_6019106352964118434[25] = 0;
   out_6019106352964118434[26] = 0;
   out_6019106352964118434[27] = 0;
   out_6019106352964118434[28] = 0;
   out_6019106352964118434[29] = 0;
   out_6019106352964118434[30] = 1;
   out_6019106352964118434[31] = 0;
   out_6019106352964118434[32] = 0;
   out_6019106352964118434[33] = 0;
   out_6019106352964118434[34] = 0;
   out_6019106352964118434[35] = 0;
   out_6019106352964118434[36] = 0;
   out_6019106352964118434[37] = 0;
   out_6019106352964118434[38] = 0;
   out_6019106352964118434[39] = 0;
   out_6019106352964118434[40] = 1;
   out_6019106352964118434[41] = 0;
   out_6019106352964118434[42] = 0;
   out_6019106352964118434[43] = 0;
   out_6019106352964118434[44] = 0;
   out_6019106352964118434[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_6019106352964118434[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_6019106352964118434[47] = -dt*stiffness_front*state[0]/state[1];
   out_6019106352964118434[48] = -dt*stiffness_front*state[0]/state[1];
   out_6019106352964118434[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_6019106352964118434[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_6019106352964118434[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_6019106352964118434[52] = dt*stiffness_front*state[0]/state[1];
   out_6019106352964118434[53] = -9.8100000000000005*dt;
   out_6019106352964118434[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_6019106352964118434[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_6019106352964118434[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6019106352964118434[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6019106352964118434[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_6019106352964118434[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_6019106352964118434[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_6019106352964118434[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6019106352964118434[62] = 0;
   out_6019106352964118434[63] = 0;
   out_6019106352964118434[64] = 0;
   out_6019106352964118434[65] = 0;
   out_6019106352964118434[66] = 0;
   out_6019106352964118434[67] = 0;
   out_6019106352964118434[68] = 0;
   out_6019106352964118434[69] = 0;
   out_6019106352964118434[70] = 1;
   out_6019106352964118434[71] = 0;
   out_6019106352964118434[72] = 0;
   out_6019106352964118434[73] = 0;
   out_6019106352964118434[74] = 0;
   out_6019106352964118434[75] = 0;
   out_6019106352964118434[76] = 0;
   out_6019106352964118434[77] = 0;
   out_6019106352964118434[78] = 0;
   out_6019106352964118434[79] = 0;
   out_6019106352964118434[80] = 1;
}
void h_25(double *state, double *unused, double *out_5509714556949694531) {
   out_5509714556949694531[0] = state[6];
}
void H_25(double *state, double *unused, double *out_3624646654024496193) {
   out_3624646654024496193[0] = 0;
   out_3624646654024496193[1] = 0;
   out_3624646654024496193[2] = 0;
   out_3624646654024496193[3] = 0;
   out_3624646654024496193[4] = 0;
   out_3624646654024496193[5] = 0;
   out_3624646654024496193[6] = 1;
   out_3624646654024496193[7] = 0;
   out_3624646654024496193[8] = 0;
}
void h_24(double *state, double *unused, double *out_1721284269319214085) {
   out_1721284269319214085[0] = state[4];
   out_1721284269319214085[1] = state[5];
}
void H_24(double *state, double *unused, double *out_3154189171981157469) {
   out_3154189171981157469[0] = 0;
   out_3154189171981157469[1] = 0;
   out_3154189171981157469[2] = 0;
   out_3154189171981157469[3] = 0;
   out_3154189171981157469[4] = 1;
   out_3154189171981157469[5] = 0;
   out_3154189171981157469[6] = 0;
   out_3154189171981157469[7] = 0;
   out_3154189171981157469[8] = 0;
   out_3154189171981157469[9] = 0;
   out_3154189171981157469[10] = 0;
   out_3154189171981157469[11] = 0;
   out_3154189171981157469[12] = 0;
   out_3154189171981157469[13] = 0;
   out_3154189171981157469[14] = 1;
   out_3154189171981157469[15] = 0;
   out_3154189171981157469[16] = 0;
   out_3154189171981157469[17] = 0;
}
void h_30(double *state, double *unused, double *out_9147164085203716881) {
   out_9147164085203716881[0] = state[4];
}
void H_30(double *state, double *unused, double *out_3495307706881256123) {
   out_3495307706881256123[0] = 0;
   out_3495307706881256123[1] = 0;
   out_3495307706881256123[2] = 0;
   out_3495307706881256123[3] = 0;
   out_3495307706881256123[4] = 1;
   out_3495307706881256123[5] = 0;
   out_3495307706881256123[6] = 0;
   out_3495307706881256123[7] = 0;
   out_3495307706881256123[8] = 0;
}
void h_26(double *state, double *unused, double *out_7176751423134518741) {
   out_7176751423134518741[0] = state[7];
}
void H_26(double *state, double *unused, double *out_116856664849560031) {
   out_116856664849560031[0] = 0;
   out_116856664849560031[1] = 0;
   out_116856664849560031[2] = 0;
   out_116856664849560031[3] = 0;
   out_116856664849560031[4] = 0;
   out_116856664849560031[5] = 0;
   out_116856664849560031[6] = 0;
   out_116856664849560031[7] = 1;
   out_116856664849560031[8] = 0;
}
void h_27(double *state, double *unused, double *out_2616145300960163738) {
   out_2616145300960163738[0] = state[3];
}
void H_27(double *state, double *unused, double *out_1320544395080831212) {
   out_1320544395080831212[0] = 0;
   out_1320544395080831212[1] = 0;
   out_1320544395080831212[2] = 0;
   out_1320544395080831212[3] = 1;
   out_1320544395080831212[4] = 0;
   out_1320544395080831212[5] = 0;
   out_1320544395080831212[6] = 0;
   out_1320544395080831212[7] = 0;
   out_1320544395080831212[8] = 0;
}
void h_29(double *state, double *unused, double *out_2891339363244669627) {
   out_2891339363244669627[0] = state[1];
}
void H_29(double *state, double *unused, double *out_4005539051195648307) {
   out_4005539051195648307[0] = 0;
   out_4005539051195648307[1] = 1;
   out_4005539051195648307[2] = 0;
   out_4005539051195648307[3] = 0;
   out_4005539051195648307[4] = 0;
   out_4005539051195648307[5] = 0;
   out_4005539051195648307[6] = 0;
   out_4005539051195648307[7] = 0;
   out_4005539051195648307[8] = 0;
}
void h_28(double *state, double *unused, double *out_5324054849208850906) {
   out_5324054849208850906[0] = state[0];
}
void H_28(double *state, double *unused, double *out_5475217348858250395) {
   out_5475217348858250395[0] = 1;
   out_5475217348858250395[1] = 0;
   out_5475217348858250395[2] = 0;
   out_5475217348858250395[3] = 0;
   out_5475217348858250395[4] = 0;
   out_5475217348858250395[5] = 0;
   out_5475217348858250395[6] = 0;
   out_5475217348858250395[7] = 0;
   out_5475217348858250395[8] = 0;
}
void h_31(double *state, double *unused, double *out_934896574071798740) {
   out_934896574071798740[0] = state[8];
}
void H_31(double *state, double *unused, double *out_3655292615901456621) {
   out_3655292615901456621[0] = 0;
   out_3655292615901456621[1] = 0;
   out_3655292615901456621[2] = 0;
   out_3655292615901456621[3] = 0;
   out_3655292615901456621[4] = 0;
   out_3655292615901456621[5] = 0;
   out_3655292615901456621[6] = 0;
   out_3655292615901456621[7] = 0;
   out_3655292615901456621[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_7549413478229087964) {
  err_fun(nom_x, delta_x, out_7549413478229087964);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_6414467327120258748) {
  inv_err_fun(nom_x, true_x, out_6414467327120258748);
}
void car_H_mod_fun(double *state, double *out_8325074459795025472) {
  H_mod_fun(state, out_8325074459795025472);
}
void car_f_fun(double *state, double dt, double *out_7025064177771911075) {
  f_fun(state,  dt, out_7025064177771911075);
}
void car_F_fun(double *state, double dt, double *out_6019106352964118434) {
  F_fun(state,  dt, out_6019106352964118434);
}
void car_h_25(double *state, double *unused, double *out_5509714556949694531) {
  h_25(state, unused, out_5509714556949694531);
}
void car_H_25(double *state, double *unused, double *out_3624646654024496193) {
  H_25(state, unused, out_3624646654024496193);
}
void car_h_24(double *state, double *unused, double *out_1721284269319214085) {
  h_24(state, unused, out_1721284269319214085);
}
void car_H_24(double *state, double *unused, double *out_3154189171981157469) {
  H_24(state, unused, out_3154189171981157469);
}
void car_h_30(double *state, double *unused, double *out_9147164085203716881) {
  h_30(state, unused, out_9147164085203716881);
}
void car_H_30(double *state, double *unused, double *out_3495307706881256123) {
  H_30(state, unused, out_3495307706881256123);
}
void car_h_26(double *state, double *unused, double *out_7176751423134518741) {
  h_26(state, unused, out_7176751423134518741);
}
void car_H_26(double *state, double *unused, double *out_116856664849560031) {
  H_26(state, unused, out_116856664849560031);
}
void car_h_27(double *state, double *unused, double *out_2616145300960163738) {
  h_27(state, unused, out_2616145300960163738);
}
void car_H_27(double *state, double *unused, double *out_1320544395080831212) {
  H_27(state, unused, out_1320544395080831212);
}
void car_h_29(double *state, double *unused, double *out_2891339363244669627) {
  h_29(state, unused, out_2891339363244669627);
}
void car_H_29(double *state, double *unused, double *out_4005539051195648307) {
  H_29(state, unused, out_4005539051195648307);
}
void car_h_28(double *state, double *unused, double *out_5324054849208850906) {
  h_28(state, unused, out_5324054849208850906);
}
void car_H_28(double *state, double *unused, double *out_5475217348858250395) {
  H_28(state, unused, out_5475217348858250395);
}
void car_h_31(double *state, double *unused, double *out_934896574071798740) {
  h_31(state, unused, out_934896574071798740);
}
void car_H_31(double *state, double *unused, double *out_3655292615901456621) {
  H_31(state, unused, out_3655292615901456621);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
