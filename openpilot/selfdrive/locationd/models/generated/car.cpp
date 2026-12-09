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
void err_fun(double *nom_x, double *delta_x, double *out_7425855505784489953) {
   out_7425855505784489953[0] = delta_x[0] + nom_x[0];
   out_7425855505784489953[1] = delta_x[1] + nom_x[1];
   out_7425855505784489953[2] = delta_x[2] + nom_x[2];
   out_7425855505784489953[3] = delta_x[3] + nom_x[3];
   out_7425855505784489953[4] = delta_x[4] + nom_x[4];
   out_7425855505784489953[5] = delta_x[5] + nom_x[5];
   out_7425855505784489953[6] = delta_x[6] + nom_x[6];
   out_7425855505784489953[7] = delta_x[7] + nom_x[7];
   out_7425855505784489953[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_2476002020858009482) {
   out_2476002020858009482[0] = -nom_x[0] + true_x[0];
   out_2476002020858009482[1] = -nom_x[1] + true_x[1];
   out_2476002020858009482[2] = -nom_x[2] + true_x[2];
   out_2476002020858009482[3] = -nom_x[3] + true_x[3];
   out_2476002020858009482[4] = -nom_x[4] + true_x[4];
   out_2476002020858009482[5] = -nom_x[5] + true_x[5];
   out_2476002020858009482[6] = -nom_x[6] + true_x[6];
   out_2476002020858009482[7] = -nom_x[7] + true_x[7];
   out_2476002020858009482[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_3240042376553586754) {
   out_3240042376553586754[0] = 1.0;
   out_3240042376553586754[1] = 0.0;
   out_3240042376553586754[2] = 0.0;
   out_3240042376553586754[3] = 0.0;
   out_3240042376553586754[4] = 0.0;
   out_3240042376553586754[5] = 0.0;
   out_3240042376553586754[6] = 0.0;
   out_3240042376553586754[7] = 0.0;
   out_3240042376553586754[8] = 0.0;
   out_3240042376553586754[9] = 0.0;
   out_3240042376553586754[10] = 1.0;
   out_3240042376553586754[11] = 0.0;
   out_3240042376553586754[12] = 0.0;
   out_3240042376553586754[13] = 0.0;
   out_3240042376553586754[14] = 0.0;
   out_3240042376553586754[15] = 0.0;
   out_3240042376553586754[16] = 0.0;
   out_3240042376553586754[17] = 0.0;
   out_3240042376553586754[18] = 0.0;
   out_3240042376553586754[19] = 0.0;
   out_3240042376553586754[20] = 1.0;
   out_3240042376553586754[21] = 0.0;
   out_3240042376553586754[22] = 0.0;
   out_3240042376553586754[23] = 0.0;
   out_3240042376553586754[24] = 0.0;
   out_3240042376553586754[25] = 0.0;
   out_3240042376553586754[26] = 0.0;
   out_3240042376553586754[27] = 0.0;
   out_3240042376553586754[28] = 0.0;
   out_3240042376553586754[29] = 0.0;
   out_3240042376553586754[30] = 1.0;
   out_3240042376553586754[31] = 0.0;
   out_3240042376553586754[32] = 0.0;
   out_3240042376553586754[33] = 0.0;
   out_3240042376553586754[34] = 0.0;
   out_3240042376553586754[35] = 0.0;
   out_3240042376553586754[36] = 0.0;
   out_3240042376553586754[37] = 0.0;
   out_3240042376553586754[38] = 0.0;
   out_3240042376553586754[39] = 0.0;
   out_3240042376553586754[40] = 1.0;
   out_3240042376553586754[41] = 0.0;
   out_3240042376553586754[42] = 0.0;
   out_3240042376553586754[43] = 0.0;
   out_3240042376553586754[44] = 0.0;
   out_3240042376553586754[45] = 0.0;
   out_3240042376553586754[46] = 0.0;
   out_3240042376553586754[47] = 0.0;
   out_3240042376553586754[48] = 0.0;
   out_3240042376553586754[49] = 0.0;
   out_3240042376553586754[50] = 1.0;
   out_3240042376553586754[51] = 0.0;
   out_3240042376553586754[52] = 0.0;
   out_3240042376553586754[53] = 0.0;
   out_3240042376553586754[54] = 0.0;
   out_3240042376553586754[55] = 0.0;
   out_3240042376553586754[56] = 0.0;
   out_3240042376553586754[57] = 0.0;
   out_3240042376553586754[58] = 0.0;
   out_3240042376553586754[59] = 0.0;
   out_3240042376553586754[60] = 1.0;
   out_3240042376553586754[61] = 0.0;
   out_3240042376553586754[62] = 0.0;
   out_3240042376553586754[63] = 0.0;
   out_3240042376553586754[64] = 0.0;
   out_3240042376553586754[65] = 0.0;
   out_3240042376553586754[66] = 0.0;
   out_3240042376553586754[67] = 0.0;
   out_3240042376553586754[68] = 0.0;
   out_3240042376553586754[69] = 0.0;
   out_3240042376553586754[70] = 1.0;
   out_3240042376553586754[71] = 0.0;
   out_3240042376553586754[72] = 0.0;
   out_3240042376553586754[73] = 0.0;
   out_3240042376553586754[74] = 0.0;
   out_3240042376553586754[75] = 0.0;
   out_3240042376553586754[76] = 0.0;
   out_3240042376553586754[77] = 0.0;
   out_3240042376553586754[78] = 0.0;
   out_3240042376553586754[79] = 0.0;
   out_3240042376553586754[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_6933838559519580849) {
   out_6933838559519580849[0] = state[0];
   out_6933838559519580849[1] = state[1];
   out_6933838559519580849[2] = state[2];
   out_6933838559519580849[3] = state[3];
   out_6933838559519580849[4] = state[4];
   out_6933838559519580849[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_6933838559519580849[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_6933838559519580849[7] = state[7];
   out_6933838559519580849[8] = state[8];
}
void F_fun(double *state, double dt, double *out_767353117358786131) {
   out_767353117358786131[0] = 1;
   out_767353117358786131[1] = 0;
   out_767353117358786131[2] = 0;
   out_767353117358786131[3] = 0;
   out_767353117358786131[4] = 0;
   out_767353117358786131[5] = 0;
   out_767353117358786131[6] = 0;
   out_767353117358786131[7] = 0;
   out_767353117358786131[8] = 0;
   out_767353117358786131[9] = 0;
   out_767353117358786131[10] = 1;
   out_767353117358786131[11] = 0;
   out_767353117358786131[12] = 0;
   out_767353117358786131[13] = 0;
   out_767353117358786131[14] = 0;
   out_767353117358786131[15] = 0;
   out_767353117358786131[16] = 0;
   out_767353117358786131[17] = 0;
   out_767353117358786131[18] = 0;
   out_767353117358786131[19] = 0;
   out_767353117358786131[20] = 1;
   out_767353117358786131[21] = 0;
   out_767353117358786131[22] = 0;
   out_767353117358786131[23] = 0;
   out_767353117358786131[24] = 0;
   out_767353117358786131[25] = 0;
   out_767353117358786131[26] = 0;
   out_767353117358786131[27] = 0;
   out_767353117358786131[28] = 0;
   out_767353117358786131[29] = 0;
   out_767353117358786131[30] = 1;
   out_767353117358786131[31] = 0;
   out_767353117358786131[32] = 0;
   out_767353117358786131[33] = 0;
   out_767353117358786131[34] = 0;
   out_767353117358786131[35] = 0;
   out_767353117358786131[36] = 0;
   out_767353117358786131[37] = 0;
   out_767353117358786131[38] = 0;
   out_767353117358786131[39] = 0;
   out_767353117358786131[40] = 1;
   out_767353117358786131[41] = 0;
   out_767353117358786131[42] = 0;
   out_767353117358786131[43] = 0;
   out_767353117358786131[44] = 0;
   out_767353117358786131[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_767353117358786131[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_767353117358786131[47] = -dt*stiffness_front*state[0]/state[1];
   out_767353117358786131[48] = -dt*stiffness_front*state[0]/state[1];
   out_767353117358786131[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_767353117358786131[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_767353117358786131[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_767353117358786131[52] = dt*stiffness_front*state[0]/state[1];
   out_767353117358786131[53] = -9.8100000000000005*dt;
   out_767353117358786131[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_767353117358786131[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_767353117358786131[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_767353117358786131[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_767353117358786131[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_767353117358786131[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_767353117358786131[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_767353117358786131[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_767353117358786131[62] = 0;
   out_767353117358786131[63] = 0;
   out_767353117358786131[64] = 0;
   out_767353117358786131[65] = 0;
   out_767353117358786131[66] = 0;
   out_767353117358786131[67] = 0;
   out_767353117358786131[68] = 0;
   out_767353117358786131[69] = 0;
   out_767353117358786131[70] = 1;
   out_767353117358786131[71] = 0;
   out_767353117358786131[72] = 0;
   out_767353117358786131[73] = 0;
   out_767353117358786131[74] = 0;
   out_767353117358786131[75] = 0;
   out_767353117358786131[76] = 0;
   out_767353117358786131[77] = 0;
   out_767353117358786131[78] = 0;
   out_767353117358786131[79] = 0;
   out_767353117358786131[80] = 1;
}
void h_25(double *state, double *unused, double *out_5862514409261658410) {
   out_5862514409261658410[0] = state[6];
}
void H_25(double *state, double *unused, double *out_282938273435904923) {
   out_282938273435904923[0] = 0;
   out_282938273435904923[1] = 0;
   out_282938273435904923[2] = 0;
   out_282938273435904923[3] = 0;
   out_282938273435904923[4] = 0;
   out_282938273435904923[5] = 0;
   out_282938273435904923[6] = 1;
   out_282938273435904923[7] = 0;
   out_282938273435904923[8] = 0;
}
void h_24(double *state, double *unused, double *out_3369661290123542867) {
   out_3369661290123542867[0] = state[4];
   out_3369661290123542867[1] = state[5];
}
void H_24(double *state, double *unused, double *out_3840863872238228059) {
   out_3840863872238228059[0] = 0;
   out_3840863872238228059[1] = 0;
   out_3840863872238228059[2] = 0;
   out_3840863872238228059[3] = 0;
   out_3840863872238228059[4] = 1;
   out_3840863872238228059[5] = 0;
   out_3840863872238228059[6] = 0;
   out_3840863872238228059[7] = 0;
   out_3840863872238228059[8] = 0;
   out_3840863872238228059[9] = 0;
   out_3840863872238228059[10] = 0;
   out_3840863872238228059[11] = 0;
   out_3840863872238228059[12] = 0;
   out_3840863872238228059[13] = 0;
   out_3840863872238228059[14] = 1;
   out_3840863872238228059[15] = 0;
   out_3840863872238228059[16] = 0;
   out_3840863872238228059[17] = 0;
}
void h_30(double *state, double *unused, double *out_5587320346977152521) {
   out_5587320346977152521[0] = state[4];
}
void H_30(double *state, double *unused, double *out_4244758056691703275) {
   out_4244758056691703275[0] = 0;
   out_4244758056691703275[1] = 0;
   out_4244758056691703275[2] = 0;
   out_4244758056691703275[3] = 0;
   out_4244758056691703275[4] = 1;
   out_4244758056691703275[5] = 0;
   out_4244758056691703275[6] = 0;
   out_4244758056691703275[7] = 0;
   out_4244758056691703275[8] = 0;
}
void h_26(double *state, double *unused, double *out_3896872512241471561) {
   out_3896872512241471561[0] = state[7];
}
void H_26(double *state, double *unused, double *out_3458565045438151301) {
   out_3458565045438151301[0] = 0;
   out_3458565045438151301[1] = 0;
   out_3458565045438151301[2] = 0;
   out_3458565045438151301[3] = 0;
   out_3458565045438151301[4] = 0;
   out_3458565045438151301[5] = 0;
   out_3458565045438151301[6] = 0;
   out_3458565045438151301[7] = 1;
   out_3458565045438151301[8] = 0;
}
void h_27(double *state, double *unused, double *out_7719981748236337536) {
   out_7719981748236337536[0] = state[3];
}
void H_27(double *state, double *unused, double *out_2021163985507760058) {
   out_2021163985507760058[0] = 0;
   out_2021163985507760058[1] = 0;
   out_2021163985507760058[2] = 0;
   out_2021163985507760058[3] = 1;
   out_2021163985507760058[4] = 0;
   out_2021163985507760058[5] = 0;
   out_2021163985507760058[6] = 0;
   out_2021163985507760058[7] = 0;
   out_2021163985507760058[8] = 0;
}
void h_29(double *state, double *unused, double *out_9121946206386794504) {
   out_9121946206386794504[0] = state[1];
}
void H_29(double *state, double *unused, double *out_3734526712377311091) {
   out_3734526712377311091[0] = 0;
   out_3734526712377311091[1] = 1;
   out_3734526712377311091[2] = 0;
   out_3734526712377311091[3] = 0;
   out_3734526712377311091[4] = 0;
   out_3734526712377311091[5] = 0;
   out_3734526712377311091[6] = 0;
   out_3734526712377311091[7] = 0;
   out_3734526712377311091[8] = 0;
}
void h_28(double *state, double *unused, double *out_4041558814772124528) {
   out_4041558814772124528[0] = state[0];
}
void H_28(double *state, double *unused, double *out_1770896440811984840) {
   out_1770896440811984840[0] = 1;
   out_1770896440811984840[1] = 0;
   out_1770896440811984840[2] = 0;
   out_1770896440811984840[3] = 0;
   out_1770896440811984840[4] = 0;
   out_1770896440811984840[5] = 0;
   out_1770896440811984840[6] = 0;
   out_1770896440811984840[7] = 0;
   out_1770896440811984840[8] = 0;
}
void h_31(double *state, double *unused, double *out_2777363067456883474) {
   out_2777363067456883474[0] = state[8];
}
void H_31(double *state, double *unused, double *out_4084773147671502777) {
   out_4084773147671502777[0] = 0;
   out_4084773147671502777[1] = 0;
   out_4084773147671502777[2] = 0;
   out_4084773147671502777[3] = 0;
   out_4084773147671502777[4] = 0;
   out_4084773147671502777[5] = 0;
   out_4084773147671502777[6] = 0;
   out_4084773147671502777[7] = 0;
   out_4084773147671502777[8] = 1;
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
void car_err_fun(double *nom_x, double *delta_x, double *out_7425855505784489953) {
  err_fun(nom_x, delta_x, out_7425855505784489953);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_2476002020858009482) {
  inv_err_fun(nom_x, true_x, out_2476002020858009482);
}
void car_H_mod_fun(double *state, double *out_3240042376553586754) {
  H_mod_fun(state, out_3240042376553586754);
}
void car_f_fun(double *state, double dt, double *out_6933838559519580849) {
  f_fun(state,  dt, out_6933838559519580849);
}
void car_F_fun(double *state, double dt, double *out_767353117358786131) {
  F_fun(state,  dt, out_767353117358786131);
}
void car_h_25(double *state, double *unused, double *out_5862514409261658410) {
  h_25(state, unused, out_5862514409261658410);
}
void car_H_25(double *state, double *unused, double *out_282938273435904923) {
  H_25(state, unused, out_282938273435904923);
}
void car_h_24(double *state, double *unused, double *out_3369661290123542867) {
  h_24(state, unused, out_3369661290123542867);
}
void car_H_24(double *state, double *unused, double *out_3840863872238228059) {
  H_24(state, unused, out_3840863872238228059);
}
void car_h_30(double *state, double *unused, double *out_5587320346977152521) {
  h_30(state, unused, out_5587320346977152521);
}
void car_H_30(double *state, double *unused, double *out_4244758056691703275) {
  H_30(state, unused, out_4244758056691703275);
}
void car_h_26(double *state, double *unused, double *out_3896872512241471561) {
  h_26(state, unused, out_3896872512241471561);
}
void car_H_26(double *state, double *unused, double *out_3458565045438151301) {
  H_26(state, unused, out_3458565045438151301);
}
void car_h_27(double *state, double *unused, double *out_7719981748236337536) {
  h_27(state, unused, out_7719981748236337536);
}
void car_H_27(double *state, double *unused, double *out_2021163985507760058) {
  H_27(state, unused, out_2021163985507760058);
}
void car_h_29(double *state, double *unused, double *out_9121946206386794504) {
  h_29(state, unused, out_9121946206386794504);
}
void car_H_29(double *state, double *unused, double *out_3734526712377311091) {
  H_29(state, unused, out_3734526712377311091);
}
void car_h_28(double *state, double *unused, double *out_4041558814772124528) {
  h_28(state, unused, out_4041558814772124528);
}
void car_H_28(double *state, double *unused, double *out_1770896440811984840) {
  H_28(state, unused, out_1770896440811984840);
}
void car_h_31(double *state, double *unused, double *out_2777363067456883474) {
  h_31(state, unused, out_2777363067456883474);
}
void car_H_31(double *state, double *unused, double *out_4084773147671502777) {
  H_31(state, unused, out_4084773147671502777);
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
