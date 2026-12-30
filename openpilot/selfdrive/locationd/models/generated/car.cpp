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
void err_fun(double *nom_x, double *delta_x, double *out_1872250976437723005) {
   out_1872250976437723005[0] = delta_x[0] + nom_x[0];
   out_1872250976437723005[1] = delta_x[1] + nom_x[1];
   out_1872250976437723005[2] = delta_x[2] + nom_x[2];
   out_1872250976437723005[3] = delta_x[3] + nom_x[3];
   out_1872250976437723005[4] = delta_x[4] + nom_x[4];
   out_1872250976437723005[5] = delta_x[5] + nom_x[5];
   out_1872250976437723005[6] = delta_x[6] + nom_x[6];
   out_1872250976437723005[7] = delta_x[7] + nom_x[7];
   out_1872250976437723005[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_987146075197492590) {
   out_987146075197492590[0] = -nom_x[0] + true_x[0];
   out_987146075197492590[1] = -nom_x[1] + true_x[1];
   out_987146075197492590[2] = -nom_x[2] + true_x[2];
   out_987146075197492590[3] = -nom_x[3] + true_x[3];
   out_987146075197492590[4] = -nom_x[4] + true_x[4];
   out_987146075197492590[5] = -nom_x[5] + true_x[5];
   out_987146075197492590[6] = -nom_x[6] + true_x[6];
   out_987146075197492590[7] = -nom_x[7] + true_x[7];
   out_987146075197492590[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_2173169337802986482) {
   out_2173169337802986482[0] = 1.0;
   out_2173169337802986482[1] = 0.0;
   out_2173169337802986482[2] = 0.0;
   out_2173169337802986482[3] = 0.0;
   out_2173169337802986482[4] = 0.0;
   out_2173169337802986482[5] = 0.0;
   out_2173169337802986482[6] = 0.0;
   out_2173169337802986482[7] = 0.0;
   out_2173169337802986482[8] = 0.0;
   out_2173169337802986482[9] = 0.0;
   out_2173169337802986482[10] = 1.0;
   out_2173169337802986482[11] = 0.0;
   out_2173169337802986482[12] = 0.0;
   out_2173169337802986482[13] = 0.0;
   out_2173169337802986482[14] = 0.0;
   out_2173169337802986482[15] = 0.0;
   out_2173169337802986482[16] = 0.0;
   out_2173169337802986482[17] = 0.0;
   out_2173169337802986482[18] = 0.0;
   out_2173169337802986482[19] = 0.0;
   out_2173169337802986482[20] = 1.0;
   out_2173169337802986482[21] = 0.0;
   out_2173169337802986482[22] = 0.0;
   out_2173169337802986482[23] = 0.0;
   out_2173169337802986482[24] = 0.0;
   out_2173169337802986482[25] = 0.0;
   out_2173169337802986482[26] = 0.0;
   out_2173169337802986482[27] = 0.0;
   out_2173169337802986482[28] = 0.0;
   out_2173169337802986482[29] = 0.0;
   out_2173169337802986482[30] = 1.0;
   out_2173169337802986482[31] = 0.0;
   out_2173169337802986482[32] = 0.0;
   out_2173169337802986482[33] = 0.0;
   out_2173169337802986482[34] = 0.0;
   out_2173169337802986482[35] = 0.0;
   out_2173169337802986482[36] = 0.0;
   out_2173169337802986482[37] = 0.0;
   out_2173169337802986482[38] = 0.0;
   out_2173169337802986482[39] = 0.0;
   out_2173169337802986482[40] = 1.0;
   out_2173169337802986482[41] = 0.0;
   out_2173169337802986482[42] = 0.0;
   out_2173169337802986482[43] = 0.0;
   out_2173169337802986482[44] = 0.0;
   out_2173169337802986482[45] = 0.0;
   out_2173169337802986482[46] = 0.0;
   out_2173169337802986482[47] = 0.0;
   out_2173169337802986482[48] = 0.0;
   out_2173169337802986482[49] = 0.0;
   out_2173169337802986482[50] = 1.0;
   out_2173169337802986482[51] = 0.0;
   out_2173169337802986482[52] = 0.0;
   out_2173169337802986482[53] = 0.0;
   out_2173169337802986482[54] = 0.0;
   out_2173169337802986482[55] = 0.0;
   out_2173169337802986482[56] = 0.0;
   out_2173169337802986482[57] = 0.0;
   out_2173169337802986482[58] = 0.0;
   out_2173169337802986482[59] = 0.0;
   out_2173169337802986482[60] = 1.0;
   out_2173169337802986482[61] = 0.0;
   out_2173169337802986482[62] = 0.0;
   out_2173169337802986482[63] = 0.0;
   out_2173169337802986482[64] = 0.0;
   out_2173169337802986482[65] = 0.0;
   out_2173169337802986482[66] = 0.0;
   out_2173169337802986482[67] = 0.0;
   out_2173169337802986482[68] = 0.0;
   out_2173169337802986482[69] = 0.0;
   out_2173169337802986482[70] = 1.0;
   out_2173169337802986482[71] = 0.0;
   out_2173169337802986482[72] = 0.0;
   out_2173169337802986482[73] = 0.0;
   out_2173169337802986482[74] = 0.0;
   out_2173169337802986482[75] = 0.0;
   out_2173169337802986482[76] = 0.0;
   out_2173169337802986482[77] = 0.0;
   out_2173169337802986482[78] = 0.0;
   out_2173169337802986482[79] = 0.0;
   out_2173169337802986482[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_494979023220730016) {
   out_494979023220730016[0] = state[0];
   out_494979023220730016[1] = state[1];
   out_494979023220730016[2] = state[2];
   out_494979023220730016[3] = state[3];
   out_494979023220730016[4] = state[4];
   out_494979023220730016[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_494979023220730016[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_494979023220730016[7] = state[7];
   out_494979023220730016[8] = state[8];
}
void F_fun(double *state, double dt, double *out_6408830509495366692) {
   out_6408830509495366692[0] = 1;
   out_6408830509495366692[1] = 0;
   out_6408830509495366692[2] = 0;
   out_6408830509495366692[3] = 0;
   out_6408830509495366692[4] = 0;
   out_6408830509495366692[5] = 0;
   out_6408830509495366692[6] = 0;
   out_6408830509495366692[7] = 0;
   out_6408830509495366692[8] = 0;
   out_6408830509495366692[9] = 0;
   out_6408830509495366692[10] = 1;
   out_6408830509495366692[11] = 0;
   out_6408830509495366692[12] = 0;
   out_6408830509495366692[13] = 0;
   out_6408830509495366692[14] = 0;
   out_6408830509495366692[15] = 0;
   out_6408830509495366692[16] = 0;
   out_6408830509495366692[17] = 0;
   out_6408830509495366692[18] = 0;
   out_6408830509495366692[19] = 0;
   out_6408830509495366692[20] = 1;
   out_6408830509495366692[21] = 0;
   out_6408830509495366692[22] = 0;
   out_6408830509495366692[23] = 0;
   out_6408830509495366692[24] = 0;
   out_6408830509495366692[25] = 0;
   out_6408830509495366692[26] = 0;
   out_6408830509495366692[27] = 0;
   out_6408830509495366692[28] = 0;
   out_6408830509495366692[29] = 0;
   out_6408830509495366692[30] = 1;
   out_6408830509495366692[31] = 0;
   out_6408830509495366692[32] = 0;
   out_6408830509495366692[33] = 0;
   out_6408830509495366692[34] = 0;
   out_6408830509495366692[35] = 0;
   out_6408830509495366692[36] = 0;
   out_6408830509495366692[37] = 0;
   out_6408830509495366692[38] = 0;
   out_6408830509495366692[39] = 0;
   out_6408830509495366692[40] = 1;
   out_6408830509495366692[41] = 0;
   out_6408830509495366692[42] = 0;
   out_6408830509495366692[43] = 0;
   out_6408830509495366692[44] = 0;
   out_6408830509495366692[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_6408830509495366692[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_6408830509495366692[47] = -dt*stiffness_front*state[0]/state[1];
   out_6408830509495366692[48] = -dt*stiffness_front*state[0]/state[1];
   out_6408830509495366692[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_6408830509495366692[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_6408830509495366692[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_6408830509495366692[52] = dt*stiffness_front*state[0]/state[1];
   out_6408830509495366692[53] = -9.8100000000000005*dt;
   out_6408830509495366692[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_6408830509495366692[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_6408830509495366692[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6408830509495366692[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6408830509495366692[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_6408830509495366692[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_6408830509495366692[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_6408830509495366692[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_6408830509495366692[62] = 0;
   out_6408830509495366692[63] = 0;
   out_6408830509495366692[64] = 0;
   out_6408830509495366692[65] = 0;
   out_6408830509495366692[66] = 0;
   out_6408830509495366692[67] = 0;
   out_6408830509495366692[68] = 0;
   out_6408830509495366692[69] = 0;
   out_6408830509495366692[70] = 1;
   out_6408830509495366692[71] = 0;
   out_6408830509495366692[72] = 0;
   out_6408830509495366692[73] = 0;
   out_6408830509495366692[74] = 0;
   out_6408830509495366692[75] = 0;
   out_6408830509495366692[76] = 0;
   out_6408830509495366692[77] = 0;
   out_6408830509495366692[78] = 0;
   out_6408830509495366692[79] = 0;
   out_6408830509495366692[80] = 1;
}
void h_25(double *state, double *unused, double *out_6345546763692434075) {
   out_6345546763692434075[0] = state[6];
}
void H_25(double *state, double *unused, double *out_7020018888109250755) {
   out_7020018888109250755[0] = 0;
   out_7020018888109250755[1] = 0;
   out_7020018888109250755[2] = 0;
   out_7020018888109250755[3] = 0;
   out_7020018888109250755[4] = 0;
   out_7020018888109250755[5] = 0;
   out_7020018888109250755[6] = 1;
   out_7020018888109250755[7] = 0;
   out_7020018888109250755[8] = 0;
}
void h_24(double *state, double *unused, double *out_452765185795731462) {
   out_452765185795731462[0] = state[4];
   out_452765185795731462[1] = state[5];
}
void H_24(double *state, double *unused, double *out_9192668487114750321) {
   out_9192668487114750321[0] = 0;
   out_9192668487114750321[1] = 0;
   out_9192668487114750321[2] = 0;
   out_9192668487114750321[3] = 0;
   out_9192668487114750321[4] = 1;
   out_9192668487114750321[5] = 0;
   out_9192668487114750321[6] = 0;
   out_9192668487114750321[7] = 0;
   out_9192668487114750321[8] = 0;
   out_9192668487114750321[9] = 0;
   out_9192668487114750321[10] = 0;
   out_9192668487114750321[11] = 0;
   out_9192668487114750321[12] = 0;
   out_9192668487114750321[13] = 0;
   out_9192668487114750321[14] = 1;
   out_9192668487114750321[15] = 0;
   out_9192668487114750321[16] = 0;
   out_9192668487114750321[17] = 0;
}
void h_30(double *state, double *unused, double *out_18047214609381786) {
   out_18047214609381786[0] = state[4];
}
void H_30(double *state, double *unused, double *out_103328546617634000) {
   out_103328546617634000[0] = 0;
   out_103328546617634000[1] = 0;
   out_103328546617634000[2] = 0;
   out_103328546617634000[3] = 0;
   out_103328546617634000[4] = 1;
   out_103328546617634000[5] = 0;
   out_103328546617634000[6] = 0;
   out_103328546617634000[7] = 0;
   out_103328546617634000[8] = 0;
}
void h_26(double *state, double *unused, double *out_6273871936568429040) {
   out_6273871936568429040[0] = state[7];
}
void H_26(double *state, double *unused, double *out_7685221866726244637) {
   out_7685221866726244637[0] = 0;
   out_7685221866726244637[1] = 0;
   out_7685221866726244637[2] = 0;
   out_7685221866726244637[3] = 0;
   out_7685221866726244637[4] = 0;
   out_7685221866726244637[5] = 0;
   out_7685221866726244637[6] = 0;
   out_7685221866726244637[7] = 1;
   out_7685221866726244637[8] = 0;
}
void h_27(double *state, double *unused, double *out_1343873496031588430) {
   out_1343873496031588430[0] = state[3];
}
void H_27(double *state, double *unused, double *out_9122622926656635880) {
   out_9122622926656635880[0] = 0;
   out_9122622926656635880[1] = 0;
   out_9122622926656635880[2] = 0;
   out_9122622926656635880[3] = 1;
   out_9122622926656635880[4] = 0;
   out_9122622926656635880[5] = 0;
   out_9122622926656635880[6] = 0;
   out_9122622926656635880[7] = 0;
   out_9122622926656635880[8] = 0;
}
void h_29(double *state, double *unused, double *out_2293576032222433920) {
   out_2293576032222433920[0] = state[1];
}
void H_29(double *state, double *unused, double *out_7409260199787084847) {
   out_7409260199787084847[0] = 0;
   out_7409260199787084847[1] = 1;
   out_7409260199787084847[2] = 0;
   out_7409260199787084847[3] = 0;
   out_7409260199787084847[4] = 0;
   out_7409260199787084847[5] = 0;
   out_7409260199787084847[6] = 0;
   out_7409260199787084847[7] = 0;
   out_7409260199787084847[8] = 0;
}
void h_28(double *state, double *unused, double *out_3054078585250040582) {
   out_3054078585250040582[0] = state[0];
}
void H_28(double *state, double *unused, double *out_9073853602357140518) {
   out_9073853602357140518[0] = 1;
   out_9073853602357140518[1] = 0;
   out_9073853602357140518[2] = 0;
   out_9073853602357140518[3] = 0;
   out_9073853602357140518[4] = 0;
   out_9073853602357140518[5] = 0;
   out_9073853602357140518[6] = 0;
   out_9073853602357140518[7] = 0;
   out_9073853602357140518[8] = 0;
}
void h_31(double *state, double *unused, double *out_8239513833588615889) {
   out_8239513833588615889[0] = state[8];
}
void H_31(double *state, double *unused, double *out_6989372926232290327) {
   out_6989372926232290327[0] = 0;
   out_6989372926232290327[1] = 0;
   out_6989372926232290327[2] = 0;
   out_6989372926232290327[3] = 0;
   out_6989372926232290327[4] = 0;
   out_6989372926232290327[5] = 0;
   out_6989372926232290327[6] = 0;
   out_6989372926232290327[7] = 0;
   out_6989372926232290327[8] = 1;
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
void car_err_fun(double *nom_x, double *delta_x, double *out_1872250976437723005) {
  err_fun(nom_x, delta_x, out_1872250976437723005);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_987146075197492590) {
  inv_err_fun(nom_x, true_x, out_987146075197492590);
}
void car_H_mod_fun(double *state, double *out_2173169337802986482) {
  H_mod_fun(state, out_2173169337802986482);
}
void car_f_fun(double *state, double dt, double *out_494979023220730016) {
  f_fun(state,  dt, out_494979023220730016);
}
void car_F_fun(double *state, double dt, double *out_6408830509495366692) {
  F_fun(state,  dt, out_6408830509495366692);
}
void car_h_25(double *state, double *unused, double *out_6345546763692434075) {
  h_25(state, unused, out_6345546763692434075);
}
void car_H_25(double *state, double *unused, double *out_7020018888109250755) {
  H_25(state, unused, out_7020018888109250755);
}
void car_h_24(double *state, double *unused, double *out_452765185795731462) {
  h_24(state, unused, out_452765185795731462);
}
void car_H_24(double *state, double *unused, double *out_9192668487114750321) {
  H_24(state, unused, out_9192668487114750321);
}
void car_h_30(double *state, double *unused, double *out_18047214609381786) {
  h_30(state, unused, out_18047214609381786);
}
void car_H_30(double *state, double *unused, double *out_103328546617634000) {
  H_30(state, unused, out_103328546617634000);
}
void car_h_26(double *state, double *unused, double *out_6273871936568429040) {
  h_26(state, unused, out_6273871936568429040);
}
void car_H_26(double *state, double *unused, double *out_7685221866726244637) {
  H_26(state, unused, out_7685221866726244637);
}
void car_h_27(double *state, double *unused, double *out_1343873496031588430) {
  h_27(state, unused, out_1343873496031588430);
}
void car_H_27(double *state, double *unused, double *out_9122622926656635880) {
  H_27(state, unused, out_9122622926656635880);
}
void car_h_29(double *state, double *unused, double *out_2293576032222433920) {
  h_29(state, unused, out_2293576032222433920);
}
void car_H_29(double *state, double *unused, double *out_7409260199787084847) {
  H_29(state, unused, out_7409260199787084847);
}
void car_h_28(double *state, double *unused, double *out_3054078585250040582) {
  h_28(state, unused, out_3054078585250040582);
}
void car_H_28(double *state, double *unused, double *out_9073853602357140518) {
  H_28(state, unused, out_9073853602357140518);
}
void car_h_31(double *state, double *unused, double *out_8239513833588615889) {
  h_31(state, unused, out_8239513833588615889);
}
void car_H_31(double *state, double *unused, double *out_6989372926232290327) {
  H_31(state, unused, out_6989372926232290327);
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
